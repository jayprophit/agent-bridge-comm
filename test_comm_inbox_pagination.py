"""Read-only bounded inbox paging with fixed sweep highwater."""
import json
import unittest
from unittest.mock import patch

from comm_http import handle_api
from comm_service import CommService, ServiceError


class TestInboxPagination(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.svc = CommService(":memory:", secret="fixture-signing", clock=lambda: self.now)
        self.addCleanup(self.svc.close)
        self.svc.register_agent("recipient", "recipient-fixture-token", ["read", "ack"])
        self.svc.register_agent("outsider", "outsider-fixture-token", ["read"])
        self.svc.register_agent("auditor", "auditor-fixture-token", ["read_all"])

    def send(self, i, *, recipient="recipient", payload=None, expiry=None):
        return self.svc.send("sender", recipient, "REPORT", {"num": i} if payload is None else payload,
                             message_id=f"message-{i}", signature_version=2, expires_at=expiry)

    def page(self, agent="recipient", **query):
        q = {"recipient": ["recipient"]}
        q.update({k: [str(v)] for k, v in query.items()})
        status, _, raw = handle_api(self.svc, "GET", "/api/inbox-page", q, b"",
                                    agent + "-fixture-token", None)
        return status, json.loads(raw), len(raw)

    def test_fixed_highwater_defers_new_arrivals_until_next_sweep(self):
        for i in range(1, 6):
            self.send(i)
        status, first, _ = self.page(limit=2)
        self.assertEqual(status, 200)
        self.assertEqual([x["message_id"] for x in first["messages"]], ["message-1","message-2"])
        self.assertTrue(first["has_more"])
        self.send(6)
        status, second, _ = self.page(limit=2, after_sequence=first["next_sequence"],
                                     through_sequence=first["through_sequence"])
        self.assertEqual(status, 200)
        self.assertEqual([x["message_id"] for x in second["messages"]], ["message-3","message-4"])
        status, last, _ = self.page(limit=2, after_sequence=second["next_sequence"],
                                    through_sequence=first["through_sequence"])
        self.assertEqual(status, 200)
        self.assertEqual([x["message_id"] for x in last["messages"]], ["message-5"])
        self.assertFalse(last["has_more"])
        self.assertEqual(last["through_sequence"], first["through_sequence"])
        self.assertGreater(self.page()[1]["through_sequence"], last["through_sequence"])

    def test_scope_and_strict_query_parameters(self):
        self.send(1)
        self.assertEqual(self.page("outsider")[0], 403)
        self.assertEqual(self.page("auditor")[0], 200)
        for query in ({"limit":0},{"limit":21},{"limit":True},{"after_sequence":-1},
                      {"after_sequence":1},{"through_sequence":-1},
                      {"after_sequence":3,"through_sequence":2},{"limit":"1.5"},
                      {"after_sequence":"99999999999999999999999999"}):
            self.assertEqual(self.page(**query)[0], 400, query)
        status, _, _ = handle_api(self.svc,"GET","/api/inbox-page",
                                  {"recipient":["recipient"],"limit":["1","2"]},
                                  b"","recipient-fixture-token",None)
        self.assertEqual(status,400)

    def test_response_byte_bound_and_forward_progress(self):
        # UTF-8 input is bounded, but JSON's escaping can triple wire size.
        for i in range(1,4):
            self.send(i,payload={"text":"😀"*90_000})
        status, p, size = self.page(limit=20)
        self.assertEqual(status,200)
        self.assertLessEqual(size,1_500_000)
        self.assertTrue(p["has_more"])
        self.assertEqual(len(p["messages"]),1)
        self.assertNotIn("payload_enc",p["messages"][0])
        p2=self.page(limit=20,after_sequence=p["next_sequence"],through_sequence=p["through_sequence"])[1]
        self.assertEqual(p2["messages"][0]["message_id"],"message-2")

    def test_corrupt_row_held_marker_allows_later_valid_row(self):
        self.send(1)
        self.send(2)
        self.svc._conn.execute("UPDATE messages SET payload='invalid-json' WHERE message_id='message-1'")
        status, p, _ = self.page()
        self.assertEqual(status,200)
        self.assertEqual(p["messages"][0],{"sequence":1,"unreadable":True})
        self.assertEqual(p["messages"][1]["message_id"],"message-2")
        self.assertFalse(p["has_more"])
        self.assertEqual(self.svc._conn.execute("SELECT status FROM messages WHERE message_id='message-1'").fetchone()[0],"queued")

    def test_acked_expired_other_recipients_excluded(self):
        self.send(1,expiry=1001.0)
        self.send(2)
        self.send(3,recipient="outsider")
        self.send(4)
        r=self.svc.get("message-2")
        self.assertTrue(self.svc.ack("message-2","recipient",expected_signature=r["signature"])["ok"])
        self.now=1002.0
        p=self.page()[1]
        self.assertEqual([r["message_id"] for r in p["messages"]],["message-4"])

    def test_unauthorised_get_does_not_decode_row(self):
        self.send(1)
        with patch.object(self.svc,"_row",side_effect=AssertionError("must not decode")) as decode:
            status, _, _ = handle_api(self.svc,"GET","/api/message/message-1",{},b"",
                                     "outsider-fixture-token",None)
        self.assertEqual(status,403)
        decode.assert_not_called()


if __name__ == "__main__":
    unittest.main()
