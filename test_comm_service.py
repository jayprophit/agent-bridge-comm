import os, tempfile, unittest
from comm_service import CommService, ServiceError

class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.svc = CommService(":memory:", secret="s3cret", max_attempts=2)

    def tearDown(self):
        self.svc.close()

    def test_send_deliver_inbox_ack_flow(self):
        r = self.svc.send("pi", "kai", "REPORT", {"msg": "hello"})
        self.assertTrue(r["ok"]); mid = r["message_id"]
        self.assertEqual(len(self.svc.inbox("kai")), 1)
        self.assertEqual(self.svc.deliver_pending(), {"delivered": 1, "failed": 0})
        self.assertEqual(self.svc.inbox("kai")[0]["status"], "delivered")
        a = self.svc.ack(mid, "kai")
        self.assertTrue(a["ok"])
        self.assertEqual(self.svc.inbox("kai"), [])
        self.assertTrue(self.svc.ack(mid, "kai")["duplicate"])

    def test_duplicate_suppression_and_replay_conflict(self):
        a = self.svc.send("pi", "kai", "INFORM", {"x": 1}, message_id="m-1")
        b = self.svc.send("pi", "kai", "INFORM", {"x": 1}, message_id="m-1")
        self.assertTrue(b["duplicate"]); self.assertEqual(a["message_id"], b["message_id"])
        c = self.svc.send("pi", "kai", "INFORM", {"x": 2}, message_id="m-1")
        self.assertFalse(c["ok"]); self.assertEqual(c["error"], "CONFLICT_REPLAY")
        self.assertEqual(len(self.svc.outbox("pi")), 1)

    def test_dedupe_key_suppresses_repeat(self):
        a = self.svc.send("pi", "kai", "NOTIFY", {"v": 1}, dedupe_key="k1")
        b = self.svc.send("pi", "kai", "NOTIFY", {"v": 1}, dedupe_key="k1")
        self.assertTrue(b["duplicate"]); self.assertEqual(a["message_id"], b["message_id"])
        c = self.svc.send("pi", "kai", "NOTIFY", {"v": 2}, dedupe_key="k1")
        self.assertFalse(c["ok"]); self.assertEqual(c["error"], "CONFLICT_REPLAY")

    def test_invalid_act_and_fields(self):
        with self.assertRaises(ServiceError):
            self.svc.send("pi", "kai", "TELEPATHY", {})
        with self.assertRaises(ServiceError):
            self.svc.send("", "kai", "INFORM", {})
        with self.assertRaises(ServiceError):
            self.svc.send("pi", "kai", "INFORM", {"bad": float("nan")})

    def test_signature_verify_and_tamper(self):
        r = self.svc.send("pi", "kai", "INFORM", {"a": 1})
        row = self.svc.get(r["message_id"])
        self.assertTrue(self.svc.verify(row))
        row["act"] = "REQUEST"
        self.assertFalse(self.svc.verify(row))
        other = CommService(":memory:", secret="wrong")
        self.assertFalse(other.verify(self.svc.get(r["message_id"])))
        other.close()

    def test_signature_verification_binds_actual_payload(self):
        mid = self.svc.send("pi", "kai", "INFORM", {"value": 1})["message_id"]
        original = self.svc.get(mid)
        self.assertTrue(self.svc.verify(original))
        self.assertFalse(self.svc.verify(dict(original, payload={"value": 2})))
        self.assertFalse(self.svc.verify(dict(original, payload_digest="bad")))
        self.assertFalse(self.svc.verify(dict(original, signature="é" * 64)))
        self.assertFalse(self.svc.verify(dict(original, key_id="unknown")))

    def test_delivery_rejects_invalid_payload_before_external_adapter(self):
        mid = self.svc.send("pi", "kai", "INFORM", {"value": 1})["message_id"]
        self.svc._conn.execute("UPDATE messages SET payload=? WHERE message_id=?",
                               ('{"value":2}', mid))
        delivered = []
        self.assertEqual(self.svc.deliver_pending(delivered.append),
                         {"delivered": 0, "failed": 1})
        self.assertEqual(delivered, [])
        self.assertNotEqual(self.svc.get(mid)["status"], "delivered")

    def test_dead_letter_retry_and_health(self):
        self.svc.send("pi", "kai", "INFORM", {"x": 1})
        def bad_adapter(msg): raise RuntimeError("network down")
        self.assertEqual(self.svc.deliver_pending(bad_adapter), {"delivered": 0, "failed": 1})
        self.assertEqual(self.svc.deliver_pending(bad_adapter)["failed"], 1)
        dl = self.svc.dead_letters(); self.assertEqual(len(dl), 1)
        self.assertFalse(self.svc.health()["ok"])
        self.assertTrue(self.svc.retry_dead(dl[0]["message_id"])["ok"])
        self.assertEqual(self.svc.deliver_pending()["delivered"], 1)
        self.assertTrue(self.svc.health()["ok"])

    def test_inbox_excludes_other_recipient_and_ack_wrong_recipient(self):
        r = self.svc.send("pi", "kai", "INFORM", {})
        self.assertEqual(self.svc.inbox("genesis"), [])
        self.assertEqual(self.svc.ack(r["message_id"], "genesis")["error"], "NOT_RECIPIENT")

    def test_offline_sync_since_sequence(self):
        a = self.svc.send("pi", "kai", "INFORM", {"n": 1})
        b = self.svc.send("pi", "kai", "INFORM", {"n": 2})
        sync = self.svc.sync("kai", 0)
        self.assertEqual(sync["count"], 2)
        self.assertEqual(sync["next_sequence"], b["sequence"])
        self.assertEqual(self.svc.sync("kai", sync["next_sequence"])["count"], 0)

    def test_persistence_across_reopen(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.sqlite3")
            s1 = CommService(p, secret="k")
            mid = s1.send("pi", "kai", "REPORT", {"ok": True})["message_id"]
            s1.close()
            s2 = CommService(p, secret="k")
            row = s2.get(mid)
            self.assertIsNotNone(row); self.assertTrue(s2.verify(row))
            s2.close()

if __name__ == "__main__":
    unittest.main()
