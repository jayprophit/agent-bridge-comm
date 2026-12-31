#!/usr/bin/env python3
"""Machine-readable qualification gate. Rejects incomplete/failing/unjustified evidence."""
import argparse, hashlib, json, os, re, shutil, sys, tempfile

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""): h.update(chunk)
    return h.hexdigest()

def evaluate(evidence_dir, manifest):
    failures = []
    def need(cond, msg):
        if not cond: failures.append(msg)
    # unittest results
    up = os.path.join(evidence_dir, "unittest-results.json")
    if not os.path.isfile(up):
        failures.append("MISSING_UNITTEST_RESULTS")
    else:
        try: u = json.load(open(up))
        except Exception: u = None; failures.append("BAD_UNITTEST_RESULTS_JSON")
        if isinstance(u, dict):
            cfg = manifest["unittest"]
            need(u.get("ok") is True, "UNITTEST_NOT_OK")
            need(isinstance(u.get("tests_run"), int) and u["tests_run"] >= cfg["min_tests"],
                 f"UNITTEST_TEST_COUNT_TOO_LOW:{u.get('tests_run')}<{cfg['min_tests']}")
            need(u.get("failures", 1) <= cfg["max_failures"], "UNITTEST_FAILURES")
            need(u.get("errors", 1) <= cfg["max_errors"], "UNITTEST_ERRORS")
            allowed = cfg.get("allowed_skips", [])
            for s in u.get("skipped", []):
                tid = str(s.get("test", "")); reason = str(s.get("reason", ""))
                match = [a for a in allowed if tid.endswith(a["test_suffix"]) and a["reason_contains"].lower() in reason.lower()]
                if not match: failures.append("UNEXPECTED_OR_UNJUSTIFIED_SKIP:" + tid[-80:])
            if u.get("load_errors"):
                failures.append("DISCOVERY_OR_LOAD_ERROR:" + str(u["load_errors"][:2])[:120])
            if manifest.get("mandatory_test_ids"):
                tests_list = u.get("tests")
                if not isinstance(tests_list, list):
                    failures.append("MISSING_PER_TEST_OUTCOMES")
                    tests_list = []
                ids = [t.get("id") for t in tests_list if isinstance(t, dict)]
                if len(ids) != len(set(ids)) or u.get("duplicates"):
                    failures.append("DUPLICATE_TEST_IDS")
                outcomes = {t.get("id"): t.get("status") for t in tests_list if isinstance(t, dict)}
                for tid in manifest.get("mandatory_test_ids", []):
                    if tid not in outcomes:
                        failures.append("MISSING_MANDATORY_TEST:" + tid)
                    elif outcomes[tid] != "passed":
                        failures.append("MANDATORY_TEST_NOT_PASSED:" + tid + ":" + str(outcomes[tid]))
                for mod in manifest.get("expected_modules", []):
                    if not any(str(tid).startswith(mod + ".") for tid in outcomes):
                        failures.append("MISSING_TEST_MODULE:" + mod)
    # live results
    lp = os.path.join(evidence_dir, "live_qualification.json")
    if not os.path.isfile(lp):
        failures.append("MISSING_LIVE_RESULTS")
    else:
        try: lv = json.load(open(lp))
        except Exception: lv = None; failures.append("BAD_LIVE_JSON")
        if isinstance(lv, dict):
            need(lv.get("ok") is True, "LIVE_NOT_OK")
            res = lv.get("results", [])
            need(lv.get("total") == len(res) and lv.get("passed") == lv.get("total"), "LIVE_COUNT_MISMATCH")
            byname = {r.get("check"): r for r in res if isinstance(r, dict)}
            for name in manifest["live"]["required_checks"]:
                if name not in byname: failures.append("MISSING_LIVE_CHECK:" + name)
                elif byname[name].get("ok") is not True: failures.append("FAILED_LIVE_CHECK:" + name)
    # supervision results
    if manifest.get("supervision"):
        sp = os.path.join(evidence_dir, "supervision.json")
        if not os.path.isfile(sp):
            failures.append("MISSING_SUPERVISION_RESULTS")
        else:
            try: sv = json.load(open(sp))
            except Exception: sv = None; failures.append("BAD_SUPERVISION_JSON")
            if isinstance(sv, dict):
                need(sv.get("ok") is True, "SUPERVISION_NOT_OK")
                sres = sv.get("results", [])
                need(sv.get("total") == len(sres) and sv.get("passed") == sv.get("total"), "SUPERVISION_COUNT_MISMATCH")
                byname = {r.get("check"): r for r in sres if isinstance(r, dict)}
                for name in manifest["supervision"]["required_checks"]:
                    if name not in byname: failures.append("MISSING_SUPERVISION_CHECK:" + name)
                    elif byname[name].get("ok") is not True: failures.append("FAILED_SUPERVISION_CHECK:" + name)
    # runtime cross-repository integration results
    if manifest.get("runtime_integration"):
        rp = os.path.join(evidence_dir, "runtime_integration.json")
        if not os.path.isfile(rp):
            failures.append("MISSING_RUNTIME_INTEGRATION_RESULTS")
        else:
            try: rv = json.load(open(rp))
            except Exception: rv = None; failures.append("BAD_RUNTIME_INTEGRATION_JSON")
            if isinstance(rv, dict):
                need(rv.get("ok") is True, "RUNTIME_INTEGRATION_NOT_OK")
                rres = rv.get("results", [])
                need(rv.get("total") == len(rres) and rv.get("passed") == rv.get("total"), "RUNTIME_INTEGRATION_COUNT_MISMATCH")
                byname = {r.get("check"): r for r in rres if isinstance(r, dict)}
                for name in manifest["runtime_integration"]["required_checks"]:
                    if name not in byname: failures.append("MISSING_RUNTIME_CHECK:" + name)
                    elif byname[name].get("ok") is not True: failures.append("FAILED_RUNTIME_CHECK:" + name)
    # browser
    bp = os.path.join(evidence_dir, "browser.json")
    if not os.path.isfile(bp):
        failures.append("MISSING_BROWSER_JSON")
    else:
        try: br = json.load(open(bp))
        except Exception: br = None; failures.append("BAD_BROWSER_JSON")
        if isinstance(br, dict):
            need(br.get("ok") is True, "BROWSER_NOT_OK")
            need(br.get("message_visible") is True, "BROWSER_MESSAGE_NOT_VISIBLE")
            need(br.get("horizontal_overflow") is False, "BROWSER_OVERFLOW")
            need(not br.get("page_errors"), "BROWSER_PAGE_ERRORS")
    # dependency versions
    fp = os.path.join(evidence_dir, "pip-freeze.txt")
    if not os.path.isfile(fp):
        failures.append("MISSING_PIP_FREEZE")
    else:
        lines = {ln.strip() for ln in open(fp) if ln.strip()}
        for dep, ver in manifest["dependencies"].items():
            if f"{dep}=={ver}" not in lines:
                failures.append(f"DEPENDENCY_VERSION_MISMATCH:{dep}!={ver}")
    # secret scan over text evidence
    pats = [(p, re.compile(p)) for p in manifest.get("secret_patterns", [])]
    for root, _, files in os.walk(evidence_dir):
        for name in files:
            if name.endswith((".png", ".sqlite3", ".zip", ".pyc")) or name in {"gate_result.json", "gate.log", "negative_control.json", "negative_control.log"}: continue
            p = os.path.join(root, name)
            try: text = open(p, encoding="utf-8", errors="replace").read()
            except Exception: continue
            for label, rx in pats:
                if rx.search(text):
                    failures.append("SECRET_PATTERN_HIT:" + os.path.relpath(p, evidence_dir) + ":" + label[:20])
    digests = {}
    gate_outputs = {"gate_result.json", "gate.log", "negative_control.json", "negative_control.log"}
    for root, _, files in os.walk(evidence_dir):
        for name in files:
            if name in gate_outputs: continue
            p = os.path.join(root, name)
            digests[os.path.relpath(p, evidence_dir)] = sha256(p)
    return {"ok": not failures, "failures": failures, "evidence_digests_sha256": digests,
            "checked_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime())}

def write_fixture(d):
    os.makedirs(d, exist_ok=True)
    m = {"unittest": {"min_tests": 2, "max_failures": 0, "max_errors": 0, "allowed_skips": [{"test_suffix": "x.skip", "reason_contains": "provider installed"}]},
         "live": {"required_checks": ["a", "b"]}, "dependencies": {"cryptography": "1.0"},
         "supervision": {"required_checks": ["sup"]},
         "runtime_integration": {"required_checks": ["rt"]},
         "mandatory_test_ids": ["mod.t2"], "expected_modules": ["mod"],
         "browser": {}, "secret_patterns": ["sk-[A-Za-z0-9]{20,}"]}
    json.dump({"tests_run": 2, "failures": 0, "errors": 0, "ok": True,
               "skipped": [{"test": "mod.x.skip", "reason": "provider installed on runner"}],
               "tests": [{"id": "mod.x.skip", "status": "skipped"}, {"id": "mod.t2", "status": "passed"}],
               "duplicates": [], "load_errors": []},
              open(os.path.join(d, "unittest-results.json"), "w"))
    json.dump({"ok": True, "total": 2, "passed": 2,
               "results": [{"check": "a", "ok": True}, {"check": "b", "ok": True}]},
              open(os.path.join(d, "live_qualification.json"), "w"))
    json.dump({"ok": True, "message_visible": True, "horizontal_overflow": False, "page_errors": []},
              open(os.path.join(d, "browser.json"), "w"))
    json.dump({"ok": True, "total": 1, "passed": 1, "results": [{"check": "sup", "ok": True}]},
              open(os.path.join(d, "supervision.json"), "w"))
    json.dump({"ok": True, "total": 1, "passed": 1, "results": [{"check": "rt", "ok": True}]},
              open(os.path.join(d, "runtime_integration.json"), "w"))
    open(os.path.join(d, "pip-freeze.txt"), "w").write("cryptography==1.0\n")
    return m

def negative_control():
    """Inject one failure at a time; gate must reject every mutation."""
    results = []
    mutations = {
        "missing_mandatory_test": lambda d, m: json.dump({"tests_run": 2, "failures": 0, "errors": 0, "ok": True, "skipped": [], "tests": [{"id": "mod.other", "status": "passed"}], "duplicates": []}, open(os.path.join(d, "unittest-results.json"), "w")),
        "unit_failure": lambda d, m: json.dump({"tests_run": 2, "failures": 1, "errors": 0, "ok": False, "skipped": []}, open(os.path.join(d, "unittest-results.json"), "w")),
        "unit_too_few_tests": lambda d, m: json.dump({"tests_run": 1, "failures": 0, "errors": 0, "ok": True, "skipped": []}, open(os.path.join(d, "unittest-results.json"), "w")),
        "unexpected_skip": lambda d, m: json.dump({"tests_run": 2, "failures": 0, "errors": 0, "ok": True, "skipped": [{"test": "mod.other.skip", "reason": "whatever"}]}, open(os.path.join(d, "unittest-results.json"), "w")),
        "missing_live_check": lambda d, m: json.dump({"ok": True, "total": 1, "passed": 1, "results": [{"check": "a", "ok": True}]}, open(os.path.join(d, "live_qualification.json"), "w")),
        "failed_live_check": lambda d, m: json.dump({"ok": True, "total": 2, "passed": 2, "results": [{"check": "a", "ok": True}, {"check": "b", "ok": False}]}, open(os.path.join(d, "live_qualification.json"), "w")),
        "browser_overflow": lambda d, m: json.dump({"ok": True, "message_visible": True, "horizontal_overflow": True, "page_errors": []}, open(os.path.join(d, "browser.json"), "w")),
        "supervision_restart_failed": lambda d, m: json.dump({"ok": False, "total": 1, "passed": 0, "results": [{"check": "sup", "ok": False}]}, open(os.path.join(d, "supervision.json"), "w")),
        "runtime_duplicate_executed": lambda d, m: json.dump({"ok": False, "total": 1, "passed": 0, "results": [{"check": "rt", "ok": False}]}, open(os.path.join(d, "runtime_integration.json"), "w")),
        "wrong_dependency": lambda d, m: open(os.path.join(d, "pip-freeze.txt"), "w").write("cryptography==9.9\n"),
        "secret_leak": lambda d, m: open(os.path.join(d, "leak.txt"), "w").write("sk-" + "A" * 24),
    }
    for name, mutate in mutations.items():
        with tempfile.TemporaryDirectory() as td:
            m = write_fixture(td)
            with tempfile.TemporaryDirectory() as clean:
                # baseline should pass
                if not evaluate(td, m)["ok"]: results.append({"mutation": "BASELINE_SHOULD_PASS", "rejected": False})
            mutate(td, m)
            res = evaluate(td, m)
            results.append({"mutation": name, "rejected": not res["ok"], "failures": res["failures"]})
    ok = all(r["rejected"] for r in results)
    return {"ok": ok, "cases": results}

def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", default="evidence")
    ap.add_argument("--manifest", default=os.path.join(here, "evidence_manifest.json"))
    ap.add_argument("--negative-control", action="store_true")
    args = ap.parse_args(argv)
    if args.negative_control:
        nc = negative_control()
        os.makedirs(args.evidence, exist_ok=True)
        with open(os.path.join(args.evidence, "negative_control.json"), "w") as f: json.dump(nc, f, indent=1)
        print(json.dumps(nc, indent=1))
        return 0 if nc["ok"] else 1
    manifest = json.load(open(args.manifest))
    result = evaluate(args.evidence, manifest)
    os.makedirs(args.evidence, exist_ok=True)
    with open(os.path.join(args.evidence, "gate_result.json"), "w") as f: json.dump(result, f, indent=1)
    print(json.dumps({"ok": result["ok"], "failures": result["failures"]}, indent=1))
    return 0 if result["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
