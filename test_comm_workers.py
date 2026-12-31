import os, tempfile, time, unittest
from comm_service import CommService
from comm_workers import WorkerRunner
from comm_http import handle_api

class WorkerTests(unittest.TestCase):
    def test_worker_auto_delivery_and_shutdown(self):
        svc = CommService(":memory:")
        runner = WorkerRunner(svc, interval=0.05)
        runner.start()
        try:
            r = svc.send("pi", "kai", "INFORM", {"x": 1})
            for _ in range(40):
                if svc.get(r["message_id"])["status"] == "delivered": break
                time.sleep(0.05)
            self.assertEqual(svc.get(r["message_id"])["status"], "delivered")
            self.assertTrue(runner.health()["running"])
            self.assertGreaterEqual(runner.health()["threads_alive"], 4)
        finally:
            runner.stop(timeout=2)
        self.assertFalse(runner.health()["running"])
        self.assertEqual(runner.health()["threads_alive"], 0)
        svc.close()

    def test_startup_recovery_requeues_abandoned_lease(self):
        svc = CommService(":memory:", clock=lambda: 1000.0)
        r = svc.send("pi", "kai", "INFORM", {})
        svc._conn.execute("UPDATE messages SET status='delivering', lease_owner='dead', lease_until=1 WHERE message_id=?", (r["message_id"],))
        runner = WorkerRunner(svc, interval=0.05)
        out = runner.startup_recovery()
        self.assertEqual(out["deliveries"]["recovered"], 1)
        self.assertEqual(svc.get(r["message_id"])["status"], "queued")
        svc.close()

    def test_worker_backup_and_retention(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "w.sqlite3")
            svc = CommService(p)
            bdir = os.path.join(d, "backups")
            runner = WorkerRunner(svc, interval=0.05, backup_dir=bdir, backup_interval=0.05)
            runner.start()
            try:
                for _ in range(40):
                    if os.path.isdir(bdir) and os.listdir(bdir): break
                    time.sleep(0.05)
                self.assertTrue(any(f.startswith("comm-backup-") for f in os.listdir(bdir)))
            finally:
                runner.stop(timeout=2); svc.close()

    def test_ready_endpoint(self):
        svc = CommService(":memory:")
        st, _, b = handle_api(svc, "GET", "/api/ready", {}, b"", None, None, None)
        self.assertEqual(st, 200); self.assertIn(b'"ready": true', b.replace(b"true", b"true"))
        svc.close()

    def test_worker_error_does_not_kill_runner(self):
        svc = CommService(":memory:")
        calls = {"n": 0}
        def adapter(msg): raise RuntimeError("boom")
        runner = WorkerRunner(svc, interval=0.05, adapter=adapter)
        svc.send("pi", "kai", "INFORM", {})
        runner.start()
        try:
            time.sleep(0.2)
            self.assertTrue(runner.health()["running"])
            self.assertGreaterEqual(runner.stats.snapshot().get("delivery", {}).get("runs", 0), 1)
        finally:
            runner.stop(timeout=2); svc.close()

if __name__ == "__main__":
    unittest.main()
