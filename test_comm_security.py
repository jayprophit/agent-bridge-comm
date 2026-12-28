import json, os, tempfile, threading, unittest
from comm_service import CommService, RateLimiter, ServiceError
from comm_http import handle_api, SECURITY_HEADERS

class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.svc = CommService(":memory:", secret="secret-one")

    def tearDown(self): self.svc.close()

    def test_agent_register_auth_scopes_revoke(self):
        self.assertTrue(self.svc.register_agent("pi", "pi-token-123456", ["send", "read"])["ok"])
        self.assertTrue(self.svc.register_agent("kai", "kai-token-123456", ["read", "ack"])["ok"])
        self.assertFalse(self.svc.register_agent("pi", "another-token-1", ["read"])["ok"])
        a = self.svc.authenticate("pi-token-123456")
        self.assertEqual(a, {"agent_id": "pi", "scopes": ["read", "send"]})
        self.assertIsNone(self.svc.authenticate("wrong"))
        self.assertTrue(self.svc.revoke_agent("pi"))
        self.assertIsNone(self.svc.authenticate("pi-token-123456"))
        with self.assertRaises(ServiceError):
            self.svc.register_agent("weak", "short", ["read"])

    def test_http_agent_isolation_and_scopes(self):
        self.svc.register_agent("alice", "alice-token-123", ["send", "read"])
        self.svc.register_agent("bob", "bob-token-12345", ["read", "ack"])
        # alice can send as herself only
        st, h, _ = handle_api(self.svc, "POST", "/api/messages", {}, json.dumps(
            {"sender": "alice", "recipient": "bob", "act": "INFORM", "payload": {"x": 1}}).encode(),
            "alice-token-123", None, None)
        self.assertEqual(st, 201); self.assertIn("Content-Security-Policy", h)
        st, _, _ = handle_api(self.svc, "POST", "/api/messages", {}, json.dumps(
            {"sender": "bob", "recipient": "bob", "act": "INFORM", "payload": {}}).encode(),
            "alice-token-123", None, None)
        self.assertEqual(st, 403)
        # alice cannot read bob's inbox; bob can
        st, _, b = handle_api(self.svc, "GET", "/api/inbox", {"recipient": ["bob"]}, b"", "alice-token-123", None, None)
        self.assertEqual(st, 403)
        st, _, b = handle_api(self.svc, "GET", "/api/inbox", {"recipient": ["bob"]}, b"", "bob-token-12345", None, None)
        self.assertEqual(st, 200); self.assertEqual(len(json.loads(b)["messages"]), 1)
        # bob lacks send scope
        st, _, _ = handle_api(self.svc, "POST", "/api/messages", {}, json.dumps(
            {"sender": "bob", "recipient": "alice", "act": "INFORM", "payload": {}}).encode(),
            "bob-token-12345", None, None)
        self.assertEqual(st, 403)
        # legacy shared token still works only when explicitly configured
        st, _, _ = handle_api(self.svc, "GET", "/api/inbox", {"recipient": ["bob"]}, b"", "legacy-tok", "legacy-tok", None)
        self.assertEqual(st, 200)

    def test_http_security_headers_on_errors_and_static(self):
        st, h, _ = handle_api(self.svc, "GET", "/api/health", {}, b"", None, None, None)
        for k, v in SECURITY_HEADERS.items(): self.assertEqual(h[k], v)
        st, h, _ = handle_api(self.svc, "GET", "/api/nope", {}, b"", None, None, None)
        self.assertIn("Content-Security-Policy", h)

    def test_key_rotation_and_old_signature_verification(self):
        r = self.svc.send("pi", "kai", "INFORM", {"v": 1})
        old = self.svc.get(r["message_id"])
        self.assertTrue(self.svc.verify(old))
        self.svc.rotate_key("k2", "secret-two")
        self.assertEqual(self.svc.health()["key_id"], "k2")
        new = self.svc.get(self.svc.send("pi", "kai", "INFORM", {"v": 2})["message_id"])
        self.assertEqual(new["key_id"], "k2")
        self.assertTrue(self.svc.verify(old))   # old key still allowed for verification
        self.assertTrue(self.svc.verify(new))
        tampered = dict(new, payload_digest="0"*64)
        self.assertFalse(self.svc.verify(tampered))

    def test_expiry_and_purge(self):
        now = [1000.0]
        svc = CommService(":memory:", clock=lambda: now[0])
        try:
            with self.assertRaises(ServiceError):
                svc.send("a", "b", "INFORM", {}, expires_at=999.0)
            svc.send("a", "b", "INFORM", {"t": 1}, expires_at=1005.0)
            self.assertEqual(len(svc.inbox("b")), 1)
            now[0] = 1006.0
            self.assertEqual(svc.inbox("b"), [])
            self.assertEqual(svc.purge_expired(), 1)
        finally: svc.close()

    def test_backup_recovery(self):
        self.svc.send("pi", "kai", "REPORT", {"m": 1})
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "backup.sqlite3")
            res = self.svc.backup(dest)
            self.assertTrue(res["ok"]); self.assertTrue(os.path.getsize(dest) > 0)
            recovered = CommService(dest, secret="secret-one")
            self.assertEqual(len(recovered.inbox("kai")), 1)
            self.assertTrue(recovered.verify_audit()["ok"])
            recovered.close()

    def test_concurrent_workers_deliver_once(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.sqlite3")
            seed = CommService(path, secret="s")
            for i in range(6):
                seed.send("pi", "kai", "INFORM", {"i": i})
            seed.close()
            seen = []
            lock = threading.Lock()
            results = []
            def worker(wid):
                svc = CommService(path, secret="s")
                try:
                    def adapter(msg):
                        with lock: seen.append(msg["message_id"])
                        return True
                    results.append(svc.deliver_pending(adapter, worker_id=wid))
                finally: svc.close()
            ts = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(3)]
            for t in ts: t.start()
            for t in ts: t.join()
            self.assertEqual(sum(r["delivered"] for r in results), 6)
            self.assertEqual(len(seen), 6); self.assertEqual(len(set(seen)), 6)

    def test_execution_idempotency_claim(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.sqlite3")
            a = CommService(path); b = CommService(path)
            try:
                ra = a.claim_execution("task-1", "msg-1")
                rb = b.claim_execution("task-1", "msg-1")
                self.assertTrue(ra["claimed"]); self.assertFalse(rb["claimed"])
                self.assertTrue(a.finish_execution("task-1", "completed"))
                self.assertEqual(b.claim_execution("task-1", "msg-1")["status"], "completed")
            finally:
                a.close(); b.close()

    def test_audit_chain_detects_tampering(self):
        self.svc.send("pi", "kai", "INFORM", {})
        self.assertEqual(self.svc.verify_audit()["ok"], True)
        self.svc._conn.execute("UPDATE audit_log SET details='{}' WHERE seq=1")
        res = self.svc.verify_audit()
        self.assertFalse(res["ok"]); self.assertEqual(res["first_bad_seq"], 1)

    def test_rate_limiter_returns_429(self):
        now = [0.0]
        lim = RateLimiter(limit=2, window_s=60, clock=lambda: now[0])
        self.svc.register_agent("pi", "pi-token-123456", ["read"])
        def call():
            return handle_api(self.svc, "GET", "/api/outbox", {"sender": ["pi"]}, b"",
                              "pi-token-123456", None, None, lim)[0]
        self.assertEqual(call(), 200); self.assertEqual(call(), 200); self.assertEqual(call(), 429)
        now[0] = 61.0
        self.assertEqual(call(), 200)

if __name__ == "__main__":
    unittest.main()
