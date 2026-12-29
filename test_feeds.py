import contextlib, io, json, unittest, os
from unittest.mock import patch
import feeds, sampling, providers, engine, control

CFG = dict(
    project="example",
    dataset="read_only",
    view="line_items",
    location="US",
    cap=67108864,
)


class FeedTests(unittest.TestCase):
    def test_boundary_and_pages(self):
        def page(project, **kw):
            return dict(
                jobComplete=True,
                jobReference=dict(jobId="abc"),
                totalRows="2",
                rows=[{"f": [{"v": json.dumps({"project_id": project})}]}],
                **kw,
            )

        with patch(
            "feeds.request",
            side_effect=[page("example", pageToken="p"), page("example")],
        ) as http:
            self.assertEqual(len(list(feeds.bq_rows(CFG, "2025-12-01"))), 2)
            query = http.call_args_list[0].kwargs["json"]
            self.assertIn("project_id=@project", query["query"])
            self.assertEqual(query["maximumBytesBilled"], str(CFG["cap"]))
            self.assertEqual(http.call_args.kwargs["params"]["pageToken"], "p")
        for bad in (page("other"), page("example")):
            with (
                patch("feeds.request", return_value=bad),
                self.assertRaises(ValueError),
            ):
                list(feeds.bq_rows(CFG, "2025-12-01"))
        with self.assertRaises(ValueError):
            feeds.table_name(dict(CFG, view="foo`"))

    def test_explicit_price(self):
        expr = dict(
            usageUnit="h",
            tieredRates=[dict(unitPrice=dict(currencyCode="USD", nanos=123456789))],
        )
        sku = dict(
            description="GPU",
            serviceRegions=["us-east1"],
            pricingInfo=[dict(pricingExpression=expr)],
        )
        with patch("feeds.db") as db:
            db.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = [
                ("compute", feeds.now(), sku)
            ]
            part = dict(sku_id="GPU", quantity="2", unit="h")
            self.assertEqual(
                feeds.components(dict(parts=[part]))["total_usd"], "0.246913578"
            )
            for bad in [
                dict(part, unit="s"),
                dict(part, quantity="NaN"),
                dict(part, quantity="bad"),
            ]:
                with self.assertRaises(ValueError):
                    feeds.components(dict(parts=[bad]))
            expr["tieredRates"] *= 2
            with self.assertRaises(ValueError):
                feeds.components(dict(parts=[part]))

    def test_raw_discount(self):
        x = dict(
            resource_name="instances/123",
            cost="1.2",
            sku_name="RAM",
            credits=[dict(amount="-0.123456"), dict(amount="0.01")],
        )
        idx = {"123": {("batch", "j", 1, "rid")}}
        value = feeds.mapped(x, idx, "a")
        self.assertEqual(
            (value["scope"], value["credit_micro"], value["category"]),
            ("attempt", 113456, "ram"),
        )
        idx["123"].add(("batch", "j2", 1, "rid"))
        self.assertEqual(feeds.mapped(x, idx, "a")["scope"], "shared")
        self.assertEqual(feeds.mapped(x, {}, "a")["scope"], "unassigned")

    def test_deltas(self):
        before = dict(time_ms=100, cgroup_cpu_us=100, net_rx_bytes=10, net_tx_bytes=10)
        after = dict(
            time_ms=1100, cgroup_cpu_us=500100, net_rx_bytes=15, net_tx_bytes=0
        )
        self.assertEqual(
            sampling.deltas(before, after), dict(cpu_cores=0.5, net_rx_bytes_per_s=5)
        )
        self.assertFalse(sampling.deltas(after, before))

    def test_colab_code(self):
        with (
            patch.dict(providers.TEMPLATES, {"test": "result=42"}),
            contextlib.redirect_stdout(io.StringIO()) as stream,
        ):
            exec(
                providers.colab_code(
                    dict(template="test", id="j", params={}, min_vram_gib=0)
                ),
                {},
            )
        data = json.loads(stream.getvalue().split("GCOMPUTE_RESULT ")[1])
        self.assertEqual(data["result"], 42)
        self.assertGreaterEqual(len(data["_samples"]), 2)

    def test_auth(self):
        for name, args in [
            ("feed_refresh", dict(feed="billing")),
            ("billing_pause", dict(paused=True)),
            ("price_live", dict(sku_id="../")),
        ]:
            with self.assertRaises(ValueError):
                control.action(name, args)
        with (
            patch("feeds.identity", return_value=(CFG, None)),
            patch("feeds.tx") as tx,
            patch("feeds.request") as api,
        ):
            r = dict(id="r", project="other", provider="gce", remote="123", created=100)
            tx.return_value.__enter__.return_value = dict(
                resources=dict(r=r),
                jobs=dict(j=dict(history=[], resource="r", ended=150)),
            )
            with self.assertRaises(ValueError):
                feeds.cloud_metrics(
                    dict(resource_id="r", metric="instance/cpu/utilization", since=10)
                )
            api.assert_not_called()

    @unittest.skipUnless(os.getenv("DB_PASSWORD"), "needs stack")
    def test_sync_transaction(self):
        # Use only connection-local temporary tables, even on an existing stack.
        with engine.db() as c:
            c.execute(
                "CREATE TEMP TABLE cloud_lines (id text primary key, exported timestamptz, raw jsonb)"
            )

            def temp():
                return contextlib.nullcontext(c)

            x = dict(
                export_time="2025-12-01T00:00:00Z",
                project_id="example",
                sku_id="x",
                cost=2,
                currency="USD",
            )
            with (
                patch("feeds.db", temp),
                patch("feeds.identity", return_value=(CFG, None)),
                patch("feeds.bq_rows", return_value=[x, x]),
            ):
                for _ in range(2):
                    feeds.bill_sync()
                rows = feeds.raw_bills(dict(sku_id="x"))["rows"]
                self.assertEqual(len(rows), 2)
                self.assertNotEqual(rows[0]["line_id"], rows[1]["line_id"])
                self.assertEqual(
                    feeds.ledger_state(engine.initial(), "auto")["ledger_source"],
                    "bigquery",
                )
