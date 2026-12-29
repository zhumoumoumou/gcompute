import unittest, tempfile, random, importlib.util
from pathlib import Path
from training import capture, restore, fit


@unittest.skipUnless(
    importlib.util.find_spec("torch"), "requires the optional PyTorch worker"
)
class TrainingTest(unittest.TestCase):
    def test_equivalent(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ckpt.pt"

            class Local:
                def __init__(self, identity):
                    self.identity = identity

                def resume(self, model, opt, **kw):
                    if not p.exists():
                        return 0
                    return restore(
                        p, Local.sha, model, opt, identity=self.identity, **kw
                    )

                def save(self, model, opt, step, **kw):
                    Local.sha = capture(
                        p, model, opt, step, identity=self.identity, **kw
                    )

            full = fit()
            with self.assertRaises(InterruptedError):
                fit(Local, True)
            random.seed(8)
            resumed = fit(Local)
            self.assertEqual(resumed["resumed_from"], 8)
            self.assertEqual(dict(resumed, resumed_from=0), full)
            print("resume equivalence:", resumed)
            p.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "checksum"):
                fit(Local)


if __name__ == "__main__":
    unittest.main()
