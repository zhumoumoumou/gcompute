import tempfile, unittest, contextlib, json, os, sys, subprocess
from pathlib import Path
from unittest.mock import patch
import device_cli as d
import build_device


class Installer(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        r = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        files = {a: r / a / p.name for a, p in d.CONFIG.items()}
        stack.enter_context(
            patch.multiple(
                d, ROOT=r, APP=r / "tool.pyz", BIN=r / "bin" / "tool", CONFIG=files
            )
        )
        self.original = b'# comment\r\n[mcp_servers.original]\r\ncommand="other"\r\n'
        d.write(files["codex"], self.original)
        d.write(files["antigravity"], b"")
        self.src = r / "cli.pyz"
        build_device.build(self.src, "local")
        self.data = self.src.read_bytes()

    def test_merge_and_remove(self):
        d.apply(list(d.CONFIG), archive=self.data)
        state = {k: p.read_bytes() for k, p in d.CONFIG.items()}
        self.assertTrue(state["codex"].startswith(self.original))
        d.apply(list(d.CONFIG), archive=self.data)
        for a, p in d.CONFIG.items():
            self.assertEqual(p.read_bytes(), state[a])
            self.assertEqual(
                d.parse(a, state[a])[d.section(a)]["gcompute"], d.config(a)
            )
        self.assertEqual(
            subprocess.check_output(
                [sys.executable, "-I", "-B", str(d.APP), "--version"], text=True
            ).strip(),
            "local",
        )
        d.apply(list(d.CONFIG), True)
        self.assertEqual(d.CONFIG["codex"].read_bytes(), self.original)
        self.assertFalse(d.APP.exists())
        self.assertFalse(d.BIN.exists())

    def test_conflict(self):
        d.write(d.CONFIG["kimi"], b'{"mcpServers":{"gcompute":{"command":"external"}}}')
        with self.assertRaises(ValueError):
            d.apply(list(d.CONFIG), archive=self.data)
        self.assertEqual(d.CONFIG["codex"].read_bytes(), self.original)
        self.assertFalse(d.APP.exists())

    def test_rollback(self):
        write = d.write

        def fail(p, raw, *args):
            if p == d.CONFIG["kimi"]:
                raise OSError("failure")
            write(p, raw, *args)

        with patch("device_cli.write", side_effect=fail), self.assertRaises(OSError):
            d.apply(list(d.CONFIG), archive=self.data)
        self.assertEqual(d.CONFIG["codex"].read_bytes(), self.original)
        self.assertFalse(d.APP.exists())

    def test_unrelated_json(self):
        orig = {"mcpServers": {"other": {"env": {"A": "B"}}}, "key": True}
        for a in ("kimi", "antigravity"):
            raw = json.dumps(orig).encode()
            self.assertEqual(d.parse(a, d.change(a, d.change(a, raw), True)), orig)

    def test_link(self):
        target = d.CONFIG["codex"]
        os.link(target, d.ROOT / "alias")
        with self.assertRaises(ValueError):
            d.apply(["codex"], archive=self.data)

    def test_urls(self):
        self.assertEqual(d.endpoint("https://example.com/"), "https://example.com/mcp")
        for bad in (
            "http://example.com",
            "https://example.com/path",
            "https://example.com?host=bad",
        ):
            with self.assertRaises(ValueError):
                d.endpoint(bad)

    def test_portable_names(self):
        from unittest.mock import Mock

        c = Mock()
        aliases = {}
        c.rpc.return_value = {
            "result": {"tools": [{"name": "credits.status"}, {"name": "machines.used"}]}
        }
        r = d.route_call(c, d.messages()[2], True, aliases)
        self.assertEqual(
            [t["name"] for t in r["result"]["tools"]],
            ["credits_status", "machines_used"],
        )
        d.route_call(c, d.messages("antigravity")[-1], True, aliases)
        self.assertEqual(c.rpc.call_args.args[0]["params"]["name"], "credits.status")
        with self.assertRaises(ValueError):
            d.portable_result(
                {"result": {"tools": [{"name": "credits_status"}]}}, aliases
            )

    def test_sync_legacy_args(self):
        x = d.config("kimi")
        x["args"].remove("--portable")
        rec = json.dumps({"mcpServers": {"gcompute": x}}).encode()
        self.assertEqual(
            d.parse("kimi", d.change("kimi", rec))["mcpServers"]["gcompute"],
            d.config("kimi"),
        )
