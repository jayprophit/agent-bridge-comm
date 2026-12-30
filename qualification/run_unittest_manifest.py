#!/usr/bin/env python3
"""Run unittest modules and write machine-readable results (evidence/unittest-results.json)."""
import io, json, os, sys, unittest

class RecordingResult(unittest.TextTestResult):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.skips = []
    def addSkip(self, test, reason):
        self.skips.append({"test": test.id(), "reason": str(reason)})
        super().addSkip(test, reason)

DEFAULT_MODULES = ["test_queue_audit", "test_queue_audit_v2", "test_comm_service", "test_comm_http",
                   "test_comm_security", "test_comm_recovery", "test_comm_crypto", "test_comm_workers", "test_comm_strict_boundary",
                   "test_qualification_gate"]

def main(argv=None):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    mods = (argv if argv is not None else sys.argv[1:]) or DEFAULT_MODULES
    loader = unittest.TestLoader()
    suite = unittest.TestSuite([loader.loadTestsFromName(m) for m in mods])
    stream = io.StringIO()
    runner = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=RecordingResult)
    res = runner.run(suite)
    text = stream.getvalue()
    sys.stdout.write(text)
    os.makedirs("evidence", exist_ok=True)
    doc = {"tests_run": res.testsRun, "failures": len(res.failures), "errors": len(res.errors),
           "skipped": res.skips, "unexpected_successes": len(getattr(res, "unexpectedSuccesses", [])),
           "ok": res.wasSuccessful() and len(res.errors) == 0 and len(res.failures) == 0}
    with open("evidence/unittest-results.json", "w") as f:
        json.dump(doc, f, indent=1)
    return 0 if doc["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
