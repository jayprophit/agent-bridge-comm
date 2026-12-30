#!/usr/bin/env python3
"""Clean-runner qualification of workers, supervisor restart and graceful shutdown."""
import json, os, signal, sqlite3, ssl, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_live_qualification as live

results = []
def check(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)[:250]})
    print(("PASS " if ok else "FAIL ") + name + (" | " + str(detail)[:160] if detail else ""), flush=True)

def main():
    os.makedirs("evidence", exist_ok=True)
    token = "sup-token-" + os.urandom(8).hex(); secret = "sup-secret-" + os.urandom(8).hex()
    with tempfile.TemporaryDirectory() as td:
        cert, key = live.make_certs(td)
        db = os.path.join(td, "sup.sqlite3"); backups = os.path.join(td, "backups"); pidfile = os.path.join(td, "child.pid")
        port = live.free_port(); base = f"https://localhost:{port}"
        ctx = ssl.create_default_context(cafile=cert)
        env = dict(os.environ, COMM_API_TOKEN=token, COMM_SIGNING_SECRET=secret)
        child_args = ["--db", db, "--host", "127.0.0.1", "--port", str(port), "--web", "web",
                      "--tls-cert", cert, "--tls-key", key, "--workers", "--worker-interval", "0.2",
                      "--backup-dir", backups, "--backup-interval", "0.6", "--rate-limit", "500"]
        sup = subprocess.Popen([sys.executable, "comm_supervisor.py", "--pidfile", pidfile,
                                "--restart-delay", "0.3", "--"] + child_args, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            ready = live.wait_ready(base, ctx, timeout=25)
            check("supervisor_ready", ready)
            if ready:
                st, h = live.call(base + "/api/health", context=ctx)
                workers = h.get("service", {}).get("workers", {})
                check("worker_health_present", st == 200 and workers.get("running") is True and workers.get("threads_alive", 0) >= 4, workers)
                st, sr = live.call(base + "/api/messages", "POST",
                                   {"sender": "pi", "recipient": "kai", "act": "REPORT", "payload": {"auto": 1}},
                                   token=token, context=ctx)
                mid = sr.get("message_id")
                delivered = False
                for _ in range(50):
                    st, row = live.call(base + f"/api/message/{mid}", token=token, context=ctx)
                    if st == 200 and row.get("message", {}).get("status") == "delivered":
                        delivered = True; break
                    time.sleep(0.15)
                check("automatic_delivery_worker", delivered, row.get("message", {}).get("status") if 'row' in dir() else "")
                # backup created by worker
                backed = False
                for _ in range(30):
                    if os.path.isdir(backups) and any(f.startswith("comm-backup-") for f in os.listdir(backups)):
                        backed = True; break
                    time.sleep(0.15)
                check("scheduled_backup_created", backed, os.listdir(backups) if os.path.isdir(backups) else "no dir")
                # kill child; supervisor must restart it
                old_pid = int(open(pidfile).read().strip())
                os.kill(old_pid, signal.SIGKILL)
                restarted = False; new_pid = None
                deadline = time.time() + 20
                while time.time() < deadline:
                    time.sleep(0.3)
                    try:
                        new_pid = int(open(pidfile).read().strip())
                    except Exception:
                        new_pid = None
                    if new_pid and new_pid != old_pid:
                        try:
                            st, _ = live.call(base + "/api/ready", context=ctx, timeout=2)
                            if st == 200:
                                restarted = True; break
                        except Exception:
                            pass
                check("supervisor_restart_after_child_kill", restarted, {"old": old_pid, "new": new_pid})
                st, row = live.call(base + f"/api/message/{mid}", token=token, context=ctx)
                check("persistence_after_supervisor_restart", st == 200 and row.get("message", {}).get("status") == "delivered", row.get("message", {}).get("status"))
                # graceful shutdown: SIGTERM supervisor exits 0 and child gone
                sup_children = [new_pid] if new_pid else []
                sup.send_signal(signal.SIGTERM)
                try:
                    rc = sup.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    rc = None; sup.kill()
                child_gone = True
                for pid in sup_children:
                    if pid:
                        try: os.kill(pid, 0); child_gone = False
                        except OSError: pass
                check("graceful_shutdown_supervisor", rc == 0 and child_gone, {"rc": rc, "child_gone": child_gone})
        finally:
            if sup.poll() is None:
                sup.terminate()
                try: sup.wait(timeout=10)
                except subprocess.TimeoutExpired: sup.kill(); sup.wait()
            log = sup.stdout.read() if sup.stdout else ""
            with open("evidence/supervisor.log", "w") as f: f.write(log)
            if os.path.exists(db):
                import shutil; shutil.copy2(db, "evidence/supervision.sqlite3")
    summary = {"ok": all(r["ok"] for r in results), "total": len(results),
               "passed": sum(1 for r in results if r["ok"]), "results": results}
    with open("evidence/supervision.json", "w") as f: json.dump(summary, f, indent=1)
    print(json.dumps({"ok": summary["ok"], "passed": summary["passed"], "total": summary["total"]}))
    return 0 if summary["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
