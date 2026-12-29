import os, sqlite3, ssl, tempfile, unittest
from comm_service import (CommService, DbRateLimiter, RateLimiter, ServiceError,
                           verified_tls_context)

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.now = [1000.0]
        self.svc = CommService(":memory:", secret="k0-secret", clock=lambda: self.now[0],
                               lease_seconds=10.0, max_attempts=2)

    def tearDown(self): self.svc.close()

    def test_abandoned_delivery_claim_recovered_after_lease(self):
        r = self.svc.send("pi", "kai", "INFORM", {"x": 1})
        # simulate crashed worker holding a lease
        self.svc._conn.execute(
            "UPDATE messages SET status='delivering', lease_owner='dead', lease_until=1005.0 WHERE message_id=?",
            (r["message_id"],))
        self.assertEqual(self.svc.recover_abandoned_deliveries(now=1004.0)["recovered"], 0)
        res = self.svc.recover_abandoned_deliveries(now=1006.0)
        self.assertEqual(res["recovered"], 1)
        row = self.svc.get(r["message_id"])
        self.assertEqual(row["status"], "queued"); self.assertEqual(row["attempts"], 1)
        self.assertIsNone(row["lease_owner"])
        self.assertEqual(self.svc.deliver_pending()["delivered"], 1)

    def test_execution_reconciliation_blocks_blind_rerun(self):
        c = self.svc.claim_execution("exec-1", "msg-1", lease_seconds=10)
        self.assertTrue(c["claimed"]); self.assertTrue(self.svc.start_execution("exec-1", lease_seconds=10))
        self.assertEqual(self.svc.reconcile_executions(now=1009.0), [])
        pending = self.svc.reconcile_executions(now=1021.0)
        self.assertEqual(len(pending), 1); self.assertEqual(pending[0]["status"], "uncertain")
        again = self.svc.claim_execution("exec-1", "msg-1")
        self.assertFalse(again["claimed"]); self.assertEqual(again["status"], "uncertain")
        self.assertTrue(self.svc.resolve_uncertain_execution("exec-1", "retry"))
        reissued = self.svc.claim_execution("exec-1", "msg-1")
        self.assertTrue(reissued["claimed"])
        self.assertTrue(self.svc.finish_execution("exec-1", "completed", claim_id=reissued["claim_id"]))

    def test_delivery_ack_execution_acceptance_are_separate_states(self):
        r = self.svc.send("pi", "kai", "REPORT", {"x": 1})
        self.assertEqual(self.svc.deliver_pending(), {"delivered": 1, "failed": 0})
        self.assertTrue(self.svc.ack(r["message_id"], "kai")["ok"])
        self.assertEqual(self.svc.health()["counts"].get("acked"), 1)
        # execution and acceptance still absent/pending
        self.assertIsNone(self.svc.get_execution("exec-1"))
        self.assertFalse(self.svc.record_acceptance("exec-1", "passed", "ev", "reviewer")["ok"])
        self.assertTrue(self.svc.claim_execution("exec-1", r["message_id"])["claimed"])
        with self.assertRaises(ServiceError):
            self.svc.finish_execution("exec-1", "bogus")
        self.assertTrue(self.svc.finish_execution("exec-1", "completed"))
        self.assertIsNone(self.svc.get_acceptance("exec-1"))
        self.assertTrue(self.svc.record_acceptance("exec-1", "passed", "evidence://1", "independent-reviewer")["ok"])
        self.assertEqual(self.svc.get_acceptance("exec-1")["status"], "passed")
        self.assertEqual(self.svc.get_execution("exec-1")["status"], "completed")

    def test_audit_anchor_detects_truncation(self):
        self.svc.send("pi", "kai", "INFORM", {})
        a = self.svc.anchor_audit("a1")
        self.assertTrue(a["ok"])
        self.svc.send("pi", "kai", "INFORM", {"x": 2})
        self.assertTrue(self.svc.verify_audit()["ok"])
        self.svc._conn.execute("DELETE FROM audit_log WHERE seq>=?", (a["seq"],))
        res = self.svc.verify_audit()
        self.assertFalse(res["ok"]); self.assertEqual(res["error"], "AUDIT_TRUNCATED")

    def test_signing_key_revocation(self):
        old = self.svc.send("pi", "kai", "INFORM", {"v": 1})
        oldrow = self.svc.get(old["message_id"])
        self.assertTrue(self.svc.verify(oldrow))
        self.svc.rotate_key("k2", "k2-secret")
        new = self.svc.send("pi", "kai", "INFORM", {"v": 2})
        newrow = self.svc.get(new["message_id"])
        self.svc.revoke_key("k0")
        self.assertFalse(self.svc.verify(oldrow))
        self.assertTrue(self.svc.verify(newrow))
        self.assertEqual(self.svc.health()["signing"], "hmac-sha256")

    def test_credential_expiry_and_token_provisioning(self):
        a = self.svc.register_agent("pi", "pi-token-123456", ["send"], expires_at=1100.0)
        self.assertTrue(a["ok"])
        self.assertIsNotNone(self.svc.authenticate("pi-token-123456"))
        prov = self.svc.provision_token("pi")
        self.assertTrue(prov["ok"]); newtok = prov["token"]
        self.assertIsNone(self.svc.authenticate("pi-token-123456"))
        self.assertIsNotNone(self.svc.authenticate(newtok))
        self.now[0] = 1101.0
        self.assertIsNone(self.svc.authenticate(newtok))
        self.assertFalse(self.svc.provision_token("missing")["ok"])
        with self.assertRaises(ServiceError):
            self.svc.register_agent("x", "x-token-123456", ["read"], expires_at=999.0)

    def test_migration_from_v1_schema(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "old.sqlite3")
            con = sqlite3.connect(p)
            con.executescript("""
            CREATE TABLE messages (sequence INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT NOT NULL UNIQUE,
              dedupe_key TEXT UNIQUE, sender TEXT NOT NULL, recipient TEXT NOT NULL, act TEXT NOT NULL,
              payload TEXT NOT NULL, payload_digest TEXT NOT NULL, signature TEXT, correlation_id TEXT,
              reply_to TEXT, status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
              last_error TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
            CREATE TABLE agents (agent_id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
              scopes TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL);
            CREATE TABLE schema_version (version INTEGER NOT NULL);
            INSERT INTO schema_version VALUES (1);
            INSERT INTO messages(message_id,sender,recipient,act,payload,payload_digest,status,created_at,updated_at)
              VALUES('old-1','pi','kai','INFORM','{}','44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a','queued',1,1);
            """)
            con.commit(); con.close()
            svc = CommService(p, secret="s")
            try:
                self.assertEqual(svc.health()["schema_version"], 6)
                cols = {r["name"] for r in svc._conn.execute("PRAGMA table_info(messages)")}
                self.assertTrue({"key_id", "expires_at", "lease_owner", "lease_until", "lease_id"} <= cols)
                self.assertIsNotNone(svc.get("old-1"))
                self.assertEqual(svc.deliver_pending()["delivered"], 1)
            finally: svc.close()

    def test_queue_bound_and_prune_acked(self):
        svc = CommService(":memory:", max_queue=2)
        try:
            a = svc.send("pi", "kai", "INFORM", {"n": 1})
            b = svc.send("pi", "kai", "INFORM", {"n": 2})
            self.assertTrue(a["ok"] and b["ok"])
            full = svc.send("pi", "kai", "INFORM", {"n": 3})
            self.assertFalse(full["ok"]); self.assertEqual(full["error"], "QUEUE_FULL")
            svc.deliver_pending(); svc.ack(a["message_id"], "kai")
            self.assertEqual(svc.prune_acked(0.0), 1)
            self.assertTrue(svc.send("pi", "kai", "INFORM", {"n": 3})["ok"])
        finally: svc.close()

    def test_db_rate_limiter_shared_across_instances(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.sqlite3")
            now = [0.0]
            a = DbRateLimiter(p, limit=2, window_s=60, clock=lambda: now[0])
            b = DbRateLimiter(p, limit=2, window_s=60, clock=lambda: now[0])
            try:
                self.assertTrue(a.allow("kai")); self.assertTrue(a.allow("kai"))
                self.assertFalse(a.allow("kai")); self.assertFalse(b.allow("kai"))
                self.assertTrue(b.allow("other"))
                now[0] = 61.0
                self.assertTrue(b.allow("kai"))
            finally:
                a.close(); b.close()

    def test_verified_tls_context_requirements(self):
        ctx = verified_tls_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        self.assertGreaterEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_2)


class SharedConnectionBoundaryTests(unittest.TestCase):
    """Direct service callers must not see or mutate another caller's transaction."""

    def _overlap_failed_send(self, operation):
        import threading
        entered = threading.Event()
        release = threading.Event()
        started = threading.Event()
        done = threading.Event()
        results = {}
        svc = CommService(":memory:", secret="synthetic-key")
        svc.register_agent("pi", "synthetic-token-123456", ["read"])
        orig = svc._audit_tx

        def paused(event_type, details):
            if event_type == "message_queued":
                entered.set()
                if not release.wait(3):
                    raise RuntimeError("test deadline")
                raise RuntimeError("forced rollback")
            return orig(event_type, details)

        svc._audit_tx = paused

        def sender():
            try:
                svc.send("pi", "kai", "REPORT", {}, message_id="pending", signature_version=2)
            except Exception as exc:
                results["send_error"] = type(exc).__name__

        def another():
            started.set()
            try:
                results["other"] = operation(svc)
            except Exception as exc:
                results["other_error"] = type(exc).__name__
            finally:
                done.set()

        a = threading.Thread(target=sender)
        b = threading.Thread(target=another)
        a.start()
        try:
            self.assertTrue(entered.wait(2))
            b.start()
            self.assertTrue(started.wait(2))
            crossed_boundary = done.wait(0.1)
        finally:
            release.set()
            a.join(3)
            if b.ident is not None:
                b.join(3)
        try:
            self.assertFalse(a.is_alive() or b.is_alive())
            self.assertEqual(results.get("send_error"), "RuntimeError")
            self.assertIsNone(svc.get("pending"))
            self.assertFalse(crossed_boundary, "direct call crossed an uncommitted transaction")
            self.assertNotIn("other_error", results)
            return svc, results["other"]
        except Exception:
            svc.close()
            raise

    def test_token_rotation_cannot_report_success_then_roll_back(self):
        svc, result = self._overlap_failed_send(lambda s: s.provision_token("pi"))
        try:
            self.assertTrue(result["ok"])
            self.assertIsNone(svc.authenticate("synthetic-token-123456"))
            self.assertEqual(svc.authenticate(result["token"])["agent_id"], "pi")
        finally:
            svc.close()

    def test_read_does_not_see_uncommitted_pending_message(self):
        svc, result = self._overlap_failed_send(lambda s: s.get("pending"))
        try:
            self.assertIsNone(result)
        finally:
            svc.close()

    def test_registration_is_not_nested_in_foreign_transaction(self):
        svc, result = self._overlap_failed_send(
            lambda s: s.register_agent("kai", "synthetic-kai-token", ["read"]))
        try:
            self.assertTrue(result["ok"])
            self.assertIsNotNone(svc.authenticate("synthetic-kai-token"))
            self.assertTrue(svc.verify_audit()["ok"])
        finally:
            svc.close()

    def test_revocation_audit_failure_rolls_back(self):
        svc = CommService(":memory:", secret="synthetic-key")
        try:
            svc.register_agent("pi", "synthetic-token-123456", ["read"])
            orig = svc._audit_tx
            def fail(event_type, details):
                if event_type == "agent_revoked":
                    raise RuntimeError("forced audit failure")
                return orig(event_type, details)
            svc._audit_tx = fail
            with self.assertRaises(RuntimeError):
                svc.revoke_agent("pi")
            self.assertFalse(svc._conn.in_transaction)
            self.assertIsNotNone(svc.authenticate("synthetic-token-123456"))
            self.assertTrue(svc.send("pi", "kai", "REPORT", {})["ok"])
        finally:
            svc.close()

    def test_backup_refuses_existing_sqlite_destination(self):
        import os
        import sqlite3
        import tempfile
        svc = CommService(":memory:", secret="synthetic-key")
        try:
            svc.send("pi", "kai", "REPORT", {"x": 1})
            with tempfile.TemporaryDirectory() as d:
                dest = os.path.join(d, "existing.sqlite")
                db = sqlite3.connect(dest)
                db.execute("CREATE TABLE keep_me (value TEXT)")
                db.execute("INSERT INTO keep_me VALUES ('preserve')")
                db.commit()
                db.close()
                with self.assertRaises(ServiceError):
                    svc.backup(dest)
                db = sqlite3.connect(dest)
                try:
                    self.assertEqual(db.execute("SELECT value FROM keep_me").fetchone()[0], "preserve")
                finally:
                    db.close()
        finally:
            svc.close()

    def test_prune_audit_failure_rolls_back(self):
        svc = CommService(":memory:", secret="synthetic-key")
        try:
            sent = svc.send("pi", "kai", "REPORT", {})
            svc.ack(sent["message_id"], "kai")
            original = svc._audit_tx
            def fail(event_type, details):
                if event_type == "acked_pruned":
                    raise RuntimeError("forced audit failure")
                return original(event_type, details)
            svc._audit_tx = fail
            with self.assertRaises(RuntimeError):
                svc.prune_acked()
            self.assertFalse(svc._conn.in_transaction)
            self.assertEqual(svc.get(sent["message_id"])["status"], "acked")
        finally:
            svc.close()

    def test_signing_rotation_failed_audit_keeps_authority(self):
        svc = CommService(":memory:", secret="synthetic-key")
        try:
            original = svc._audit_tx
            def fail(event_type, details):
                if event_type in ("signing_key_rotated", "key_revoked"):
                    raise RuntimeError("forced audit failure")
                return original(event_type, details)
            svc._audit_tx = fail
            with self.assertRaises(RuntimeError):
                svc.rotate_key("k1", "other-synthetic-key")
            with self.assertRaises(RuntimeError):
                svc.revoke_key("k0")
            self.assertEqual(svc.active_key_id, "k0")
            self.assertTrue(svc.verify(svc.get(svc.send("pi", "kai", "REPORT", {})["message_id"])))
            self.assertFalse(svc._conn.in_transaction)
        finally:
            svc.close()

    def test_delivery_callback_does_not_hold_service_lock(self):
        import threading
        svc = CommService(":memory:", secret="synthetic-key")
        try:
            svc.send("pi", "kai", "REPORT", {})
            observed = []
            def adapter(row):
                t = threading.Thread(target=lambda: observed.append(svc.health()["counts"]["delivering"]))
                t.start()
                t.join(2)
                return not t.is_alive()
            self.assertEqual(svc.deliver_pending(adapter)["delivered"], 1)
            self.assertEqual(observed, [1])
        finally:
            svc.close()

    def test_backup_exclusive_preserves_real_wal_snapshot(self):
        import os
        import sqlite3
        import tempfile
        import threading
        with tempfile.TemporaryDirectory() as d:
            source = os.path.join(d, "source.sqlite")
            dest = os.path.join(d, "backup.sqlite")
            svc = CommService(source, secret="synthetic-key")
            other = CommService(source, secret="synthetic-key")
            barrier = threading.Barrier(2)
            results = []
            try:
                sent = svc.send("pi", "kai", "REPORT", {"x": 1}, signature_version=2)
                def run(instance):
                    barrier.wait()
                    try:
                        results.append(instance.backup(dest)["ok"])
                    except ServiceError:
                        results.append(False)
                a, b = threading.Thread(target=run, args=(svc,)), threading.Thread(target=run, args=(other,))
                a.start()
                b.start()
                a.join(5)
                b.join(5)
                self.assertFalse(a.is_alive() or b.is_alive())
                self.assertEqual(sorted(results), [False, True])
                self.assertFalse(any(p.startswith(".comm-backup-") for p in os.listdir(d)))
                if os.name == "posix":
                    self.assertEqual(os.stat(dest).st_mode & 0o777, 0o600)
                restored = CommService(dest, secret="synthetic-key")
                try:
                    row = restored.get(sent["message_id"])
                    self.assertEqual(row["payload"], {"x": 1})
                    self.assertTrue(restored.verify(row))
                    self.assertTrue(restored.verify_audit()["ok"])
                finally:
                    restored.close()
                with self.assertRaises(ServiceError):
                    svc.backup(source)
                orphan = os.path.join(d, "sidecar.sqlite")
                with open(orphan + "-wal", "wb") as f:
                    f.write(b"preserve")
                with self.assertRaises(ServiceError):
                    svc.backup(orphan)
                self.assertFalse(os.path.exists(orphan))
                with open(orphan + "-wal", "rb") as f:
                    self.assertEqual(f.read(), b"preserve")
            finally:
                svc.close()
                other.close()


if __name__ == "__main__":
    unittest.main()
