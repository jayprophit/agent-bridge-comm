import json, os, tempfile, unittest
from qualification.qualification_gate import evaluate, negative_control, write_fixture

class GateTests(unittest.TestCase):
    def test_good_fixture_passes(self):
        with tempfile.TemporaryDirectory() as d:
            m = write_fixture(d)
            self.assertTrue(evaluate(d, m)["ok"])
    def test_missing_evidence_fails(self):
        with tempfile.TemporaryDirectory() as d:
            res = evaluate(d, {"unittest": {"min_tests": 1, "max_failures": 0, "max_errors": 0},
                               "live": {"required_checks": []}, "dependencies": {}, "secret_patterns": []})
            self.assertFalse(res["ok"])
    def test_unexpected_skip_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            m = write_fixture(d)
            json.dump({"tests_run": 2, "failures": 0, "errors": 0, "ok": True,
                       "skipped": [{"test": "x.other", "reason": "because"}]},
                      open(os.path.join(d, "unittest-results.json"), "w"))
            res = evaluate(d, m)
            self.assertFalse(res["ok"]); self.assertTrue(any("SKIP" in f for f in res["failures"]))
    def test_secret_leak_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            m = write_fixture(d)
            open(os.path.join(d, "leak.txt"), "w").write("sk-" + "A" * 24)
            self.assertFalse(evaluate(d, m)["ok"])
    def test_negative_control_rejects_every_injected_failure(self):
        nc = negative_control()
        self.assertTrue(nc["ok"], nc)
        self.assertGreaterEqual(len(nc["cases"]), 8)

if __name__ == "__main__":
    unittest.main()
