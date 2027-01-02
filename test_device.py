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
