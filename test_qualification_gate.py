import gc, os, tempfile, unittest, warnings
from pathlib import Path
from qualification.qualification_gate import _write_json, evaluate, negative_control, write_fixture

class GateTests(unittest.TestCase):
    def test_good_fixture_passes(self):
        with tempfile.TemporaryDirectory() as d:
            m = write_fixture(d)
            self.assertTrue(evaluate(d, m)["ok"])
    def test_gate_outputs_are_not_self_referential_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            m = write_fixture(d)
            with open(os.path.join(d, "gate.log"), "w") as log:
                log.write("initial output")
            result = evaluate(d, m)
            self.assertTrue(result["ok"])
            self.assertNotIn("gate.log", result["evidence_digests_sha256"])
            self.assertIn("unittest-results.json", result["evidence_digests_sha256"])

    def test_missing_evidence_fails(self):
        with tempfile.TemporaryDirectory() as d:
            res = evaluate(d, {"unittest": {"min_tests": 1, "max_failures": 0, "max_errors": 0},
                               "live": {"required_checks": []}, "dependencies": {}, "secret_patterns": []})
            self.assertFalse(res["ok"])
    def test_unexpected_skip_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            m = write_fixture(d)
            _write_json({"tests_run": 2, "failures": 0, "errors": 0, "ok": True,
                       "skipped": [{"test": "x.other", "reason": "because"}]}, Path(d, "unittest-results.json"))
            res = evaluate(d, m)
            self.assertFalse(res["ok"]); self.assertTrue(any("SKIP" in f for f in res["failures"]))
    def test_secret_leak_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            m = write_fixture(d)
            Path(d, "leak.txt").write_text("sk-" + "A" * 24, encoding="utf-8")
            self.assertFalse(evaluate(d, m)["ok"])
    def test_negative_control_rejects_every_injected_failure(self):
        # Collect earlier tests outside this check so it measures only the gate.
        gc.collect()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            nc = negative_control()
            gc.collect()
        leaks = [str(w.message) for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(leaks, [])
        self.assertTrue(nc["ok"], nc)
        self.assertGreaterEqual(len(nc["cases"]), 8)

if __name__ == "__main__":
    unittest.main()
