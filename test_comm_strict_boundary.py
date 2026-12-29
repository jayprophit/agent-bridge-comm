"""Regression qualification for exact replay, access and signed expiry."""
import json
import unittest
from comm_service import CommService, ServiceError
from comm_http import handle_api


class StrictBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.svc = CommService(":memory:", secret="test-key", clock=lambda: self.now, max_queue=2)
        self.addCleanup(self.svc.close)
        for agent, scopes in (("sender", ["send"]), ("recipient", ["read", "ack"]),
                              ("auditor", ["read_all"]), ("outsider", ["read"])):
            self.svc.register_agent(agent, agent + "-test-token", scopes)

    def api(self, method, path, agent, data=None):
        raw = data if isinstance(data, bytes) else (json.dumps(data).encode() if data is not None else b"")
        status, _, body = handle_api(self.svc, method, path, {}, raw, agent + "-test-token", None)
        return status, json.loads(body)

    def send(self, **kw):
        return self.svc.send("sender", "recipient", "REPORT", {"x": 1}, **kw)

    def test_read_scope_and_identity(self):
        mid = self.send()["message_id"]
        path = "/api/message/" + mid
        for agent, status in (("sender", 403), ("outsider", 403), ("recipient", 200), ("auditor", 200)):
            self.assertEqual(self.api("GET", path, agent)[0], status)

    def test_strict_json_and_typed_fields(self):
        invalid = [
            b'{"sender":"sender","sender":"sender","recipient":"recipient","act":"REPORT","payload":{}}',
            b'{"sender":"sender","recipient":"recipient","act":"REPORT","payload":{"x":NaN}}',
            b'{"sender":"sender","recipient":"recipient","act":"REPORT","payload":{"x":1e999}}',
            {"sender":"sender","recipient":3,"act":"REPORT","payload":{}},
            {"sender":"sender","recipient":"recipient","act":["REPORT"],"payload":{}},
        ]
        for data in invalid:
            self.assertEqual(self.api("POST", "/api/messages", "sender", data)[0], 400)
        self.assertEqual(self.svc.outbox("sender"), [])

    def test_exact_replay_metadata_and_capacity(self):
        params = {"message_id":"m1", "dedupe_key":"d1", "correlation_id":"c1", "reply_to":"r1",
                  "expires_at":1100.0}
        self.assertTrue(self.send(**params)["ok"])
        self.assertTrue(self.send(message_id="m2", dedupe_key="d2")["ok"])
        self.assertTrue(self.send(**params)["duplicate"])
        for key, different in (("correlation_id","c2"),("reply_to","r2"),("expires_at",1200.0),
                               ("dedupe_key","d2"),("message_id","m2")):
            result = self.send(**dict(params, **{key:different}))
            self.assertEqual(result["error"], "CONFLICT_REPLAY")
        self.assertEqual(len(self.svc.outbox("sender")), 2)

    def test_signed_expiry_and_http_passthrough(self):
        data = {"sender":"sender","recipient":"recipient","act":"REPORT","payload":{},
                "message_id":"exp","expires_at":1002.0,"signature_version":2}
        self.assertEqual(self.api("POST","/api/messages","sender",data)[0], 201)
        row = self.svc.get("exp")
        self.assertEqual(row["expires_at"],1002.0)
        self.assertEqual(row["signature_version"],2)
        self.assertTrue(self.svc.verify(row))
        for fields in ({"expires_at":1100.0},{"message_id":"transplant"},{"signature_version":1},
                       {"key_id":None}):
            self.assertFalse(self.svc.verify(dict(row, **fields)))
        self.now = 1003.0
        self.assertEqual(self.svc.ack("exp","recipient")["error"], "MESSAGE_EXPIRED")
        self.assertEqual(self.svc.get("exp")["status"],"queued")

    def test_reject_nonfinite_expiry_and_agent_expiry(self):
        for v in (float("nan"),float("inf"),True,10**1000):
            with self.assertRaises(ServiceError):
                self.send(expires_at=v)
            with self.assertRaises(ServiceError):
                self.svc.register_agent("invalid","invalid-test-token",["read"],expires_at=v)

    def test_ack_revocation_and_corruption(self):
        first = self.send(message_id="one")["message_id"]
        second = self.send(message_id="two")["message_id"]
        self.svc._conn.execute("UPDATE messages SET payload='{}' WHERE message_id=?", (first,))
        self.assertEqual(self.svc.ack(first,"recipient")["error"],"MESSAGE_INTEGRITY_FAILED")
        self.svc.revoke_key("k0")
        self.assertEqual(self.svc.ack(second,"recipient")["error"],"MESSAGE_SIGNATURE_INVALID")
        self.assertEqual(self.svc.get(second)["status"],"queued")
        with self.assertRaises(ServiceError):
            self.send(message_id="new-after-revocation")

    def test_v2_no_expiry_and_historical_v1(self):
        v1 = self.svc.get(self.send(message_id="legacy")["message_id"])
        v2 = self.svc.get(self.send(message_id="new", signature_version=2)["message_id"])
        self.assertTrue(self.svc.verify(v1))
        self.assertTrue(self.svc.verify(v2))
        self.assertFalse(self.svc.verify(dict(v1, expires_at=1100.0)))
        self.assertFalse(self.svc.verify(dict(v2, message_id="transplant")))
        self.assertFalse(self.svc.verify(dict(v2, signature_version=1)))
        self.assertFalse(self.svc.verify(dict(v2, expires_at=1100.0)))

    def test_v2_ack_requires_exact_signature(self):
        mid = self.send(message_id="ack-v2", signature_version=2)["message_id"]
        signature = self.svc.get(mid)["signature"]
        path = "/api/message/" + mid + "/ack"
        for signature_input in (None, "0"*64):
            status, result = self.api("POST", path, "recipient",
                                      {"recipient":"recipient","expected_signature":signature_input})
            self.assertEqual(status,409)
            self.assertEqual(result["error"],"ACK_SIGNATURE_MISMATCH")
        self.assertEqual(self.svc.get(mid)["status"], "queued")
        self.assertEqual(self.api("POST", path, "recipient",
                                  {"recipient":"recipient","expected_signature":signature})[0],200)
        self.assertEqual(self.api("POST", path, "recipient",
                                  {"recipient":"recipient","expected_signature":signature})[1]["duplicate"],True)
        self.assertEqual(self.api("POST", path, "recipient",
                                  {"recipient":"recipient","expected_signature":"0"*64})[0],409)

    def test_expired_dead_letter_not_requeued(self):
        mid = self.send(message_id="dead", expires_at=1010.0)["message_id"]
        self.svc._conn.execute("UPDATE messages SET status='dead' WHERE message_id=?", (mid,))
        self.now = 1011.0
        self.assertFalse(self.svc.retry_dead(mid)["ok"])
        self.assertEqual(self.svc.get(mid)["status"], "dead")


if __name__ == "__main__":
    unittest.main()
