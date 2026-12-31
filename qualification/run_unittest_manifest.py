#!/usr/bin/env python3
"""Run unittest modules and write machine-readable per-test results."""
import io, json, os, sys, unittest

class RecordingResult(unittest.TextTestResult):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.skips = []
        self.tests = {}
        self.duplicates = []
    def _rec(self, test, status):
        tid = test.id()
        if tid in self.tests:
            self.duplicates.append(tid)
        else:
            self.tests[tid] = status
    def addSuccess(self, test):
        super().addSuccess(test); self._rec(test, "passed")
    def addFailure(self, test, err):
        super().addFailure(test, err); self._rec(test, "failed")
    def addError(self, test, err):
        super().addError(test, err); self._rec(test, "error")
    def addSkip(self, test, reason):
        super().addSkip(test, reason); self._rec(test, "skipped")
        self.skips.append({"test": test.id(), "reason": str(reason)})

DEFAULT_MODULES = ["test_queue_audit", "test_queue_audit_v2", "test_comm_service", "test_comm_http",
                   "test_comm_security", "test_comm_recovery", "test_comm_crypto", "test_comm_workers",
                   "test_comm_strict_boundary", "test_comm_adapters", "test_comm_transports",
                   "test_comm_ws", "test_comm_a2a_mcp", "test_qualification_gate"]

def main(argv=None):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    mods = (argv if argv is not None else sys.argv[1:]) or DEFAULT_MODULES
    loader = unittest.TestLoader()
    load_errors = []
    suites = []
    for m in mods:
        try:
            suites.append(loader.loadTestsFromName(m))
        except Exception as e:
            load_errors.append({"module": m, "error": str(e)[:160]})
    suite = unittest.TestSuite(suites)
    stream = io.StringIO()
    runner = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=RecordingResult)
    res = runner.run(suite)
    text = stream.getvalue()
    sys.stdout.write(text)
    os.makedirs("evidence", exist_ok=True)
    doc = {"tests_run": res.testsRun, "failures": len(res.failures), "errors": len(res.errors),
           "skipped": res.skips, "unexpected_successes": len(getattr(res, "unexpectedSuccesses", [])),
           "tests": [{"id": k, "status": v} for k, v in sorted(res.tests.items())],
           "duplicates": res.duplicates, "load_errors": load_errors,
           "ok": res.wasSuccessful() and len(res.errors) == 0 and len(res.failures) == 0
                 and not res.duplicates and not load_errors}
    with open("evidence/unittest-results.json", "w") as f:
        json.dump(doc, f, indent=1)
    return 0 if doc["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
