#!/usr/bin/env python3
"""Cross-repository runtime integration: Agent-Bridge adapter <-> live Comm HTTPS server."""
import argparse, hashlib, json, os, signal, ssl, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_live_qualification as live

results = []
def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:250]})
    print(("PASS " if ok else "FAIL ") + name + (" | " + str(detail)[:160] if detail else ""), flush=True)

class FileLedger:
    def __init__(self, path):
        self.path = path
        self.rows = json.load(open(path)) if os.path.exists(path) else {}
    def _save(self): json.dump(self.rows, open(self.path, "w"))
    def claim(self, key, message_id):
        if key in self.rows: return {"claimed": False, **self.rows[key]}
        self.rows[key] = {"status": "claimed", "message_id": message_id}; self._save()
        return {"claimed": True, "status": "claimed", "message_id": message_id}
    def complete(self, key, status, evidence):
        self.rows[key].update(status=status, evidence=evidence); self._save()
    def get(self, key): return self.rows.get(key)

def analyze_task(payload):
    files = payload.get("files") or []
    if not files or len(files) > 20: raise ValueError("bounded task requires 1..20 files")
    out = {}
    for rel in files:
        if not isinstance(rel, str) or rel.startswith("/") or ".." in rel: raise ValueError("bad path")
        data = open(rel, "rb").read()
        out[rel] = {"bytes": len(data), "lines": data.count(b"\n"), "sha256": hashlib.sha256(data).hexdigest()}
    return {"task": "bounded_repo_analysis", "files": out, "total_lines": sum(v["lines"] for v in out.values())}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent-bridge", required=True, help="path to pinned Agent-Bridge checkout")
    args = ap.parse_args()
    sys.path.insert(0, os.path.abspath(args.agent_bridge))
    from engineering_bridge.comm_runtime_adapter import CommHttpClient, RuntimeAdapter, digest
    os.makedirs("evidence", exist_ok=True)
    token = "rt-token-" + os.urandom(8).hex(); secret = "rt-secret-" + os.urandom(8).hex()
    with tempfile.TemporaryDirectory() as td:
        cert, key = live.make_certs(td)
        db = os.path.join(td, "rt.sqlite3"); port = live.free_port(); base = f"https://localhost:{port}"
        ctx = ssl.create_default_context(cafile=cert)
        proc = live.start_server(port, db, cert, key, token, secret,
                                 ["--workers", "--worker-interval", "0.2"])
        try:
            check("runtime_server_ready", live.wait_ready(base, ctx, timeout=25))
            client = CommHttpClient(base, token, cafile=cert)
            sent = client.send("kai", "pi", "REQUEST",
                               {"task": "bounded_repo_analysis", "files": ["comm_http.py", "comm_service.py"]},
                               message_id="rt-req-1")
            check("request_message_published", sent.get("ok") is True and not sent.get("duplicate"), sent)
            inbox = client.inbox("pi")
            messages = inbox.get("messages", [])
            self_msg = next((m for m in messages if m.get("message_id") == "rt-req-1"), None)
            check("authenticated_message_received", self_msg is not None and self_msg.get("act") == "REQUEST")
            calls = []
            ledger = FileLedger(os.path.join(td, "ledger.json"))
            def handler(payload):
                calls.append(1); return analyze_task(payload)
            adapter = RuntimeAdapter(client, recipient="pi", allowed_senders=("kai",),
                                     handlers={"REQUEST": handler}, ledger=ledger)
            bad = adapter.process({"message_id": "evil-1", "sender": "evil", "recipient": "pi", "act": "REQUEST", "payload": {}})
            check("sender_authority_enforced", bad.get("error") == "UNAUTHORISED_SENDER", bad)
            res = adapter.process(self_msg)
            check("real_bounded_task_executed", res.get("ok") and len(calls) == 1 and res.get("result", {}).get("total_lines", 0) > 0, res.get("evidence"))
            check("evidence_digest_recorded", res.get("evidence") == digest(res.get("result")), res.get("evidence"))
            row = client.get("rt-req-1")
            check("signature_bound_acknowledgement", row.get("message", {}).get("status") == "acked" and row.get("signature_valid") is True, row.get("message", {}).get("status"))
            published = client.send("pi", "kai", "REPORT",
                                    {"execution_message_id": "rt-req-1", "evidence": res.get("evidence"),
                                     "result": res.get("result")}, dedupe_key="rt-evidence-1")
            check("result_published", published.get("ok") is True and bool(published.get("message_id")), published)
            dup_pub = client.send("pi", "kai", "REPORT",
                                  {"execution_message_id": "rt-req-1", "evidence": res.get("evidence"),
                                   "result": res.get("result")}, dedupe_key="rt-evidence-1")
            check("duplicate_result_suppressed", dup_pub.get("duplicate") is True, dup_pub)
            dup = adapter.process(self_msg)
            check("duplicate_delivery_no_reexecution", dup.get("duplicate") is True and len(calls) == 1, {"calls": len(calls), "dup": dup.get("duplicate")})
            proc.terminate()
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            proc = live.start_server(port, db, cert, key, token, secret)
            check("runtime_server_restarted", live.wait_ready(base, ctx, timeout=25))
            client2 = CommHttpClient(base, token, cafile=cert)
            adapter2 = RuntimeAdapter(client2, recipient="pi", allowed_senders=("kai",),
                                      handlers={"REQUEST": handler}, ledger=FileLedger(os.path.join(td, "ledger.json")))
            dup2 = adapter2.process(self_msg)
            check("restart_duplicate_no_reexecution", dup2.get("duplicate") is True and len(calls) == 1, {"calls": len(calls)})
            persisted = client2.get(published["message_id"])
            check("result_survives_restart", persisted.get("ok") is True and persisted.get("signature_valid") is True)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=10)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()
    summary = {"ok": all(r["ok"] for r in results), "total": len(results),
               "passed": sum(1 for r in results if r["ok"]), "results": results}
    json.dump(summary, open("evidence/runtime_integration.json", "w"), indent=1)
    print(json.dumps({"ok": summary["ok"], "passed": summary["passed"], "total": summary["total"]}))
    return 0 if summary["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
