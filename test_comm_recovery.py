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

if __name__ == "__main__":
    unittest.main()
