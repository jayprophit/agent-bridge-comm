import json, os, tempfile, unittest
from comm_service import CommService
from comm_http import handle_api

class HttpTests(unittest.TestCase):
    def setUp(self):
        self.svc = CommService(":memory:", secret="sec")
        self.tok = "test-token"
        self.web = os.path.join(os.path.dirname(__file__), "web")
    def tearDown(self): self.svc.close()

    def call(self, method, path, body=None, token="test-token", query=None):
        raw = b"" if body is None else json.dumps(body).encode()
        return handle_api(self.svc, method, path, query or {}, raw, token, self.tok, self.web)

    def test_health_no_auth(self):
        st, _, b = handle_api(self.svc, "GET", "/api/health", {}, b"", None, self.tok, self.web)
        self.assertEqual(st, 200); self.assertTrue(json.loads(b)["ok"])

    def test_api_requires_token(self):
        st, _, _ = self.call("GET", "/api/inbox", token=None, query={"recipient": ["kai"]})
        self.assertEqual(st, 401)
        st2, _, _ = handle_api(self.svc, "GET", "/api/inbox", {"recipient": ["kai"]}, b"", None, None, self.web)
        self.assertEqual(st2, 503)

    def test_send_list_ack_flow(self):
        st, _, b = self.call("POST", "/api/messages", {"sender": "pi", "recipient": "kai",
                                                       "act": "REPORT", "payload": {"hello": "world"}})
        self.assertEqual(st, 201); mid = json.loads(b)["message_id"]
        st, _, b = self.call("GET", "/api/inbox", query={"recipient": ["kai"]})
        self.assertEqual(st, 200); self.assertEqual(len(json.loads(b)["messages"]), 1)
        st, _, _ = self.call("POST", f"/api/message/{mid}/ack", {"recipient": "kai"})
        self.assertEqual(st, 200)
        st, _, _ = self.call("GET", f"/api/message/{mid}")
        self.assertEqual(st, 200)

    def test_duplicate_and_conflict_status_codes(self):
        body = {"sender": "pi", "recipient": "kai", "act": "INFORM", "payload": {"x": 1}, "message_id": "m1"}
        self.assertEqual(self.call("POST", "/api/messages", body)[0], 201)
        self.assertEqual(self.call("POST", "/api/messages", body)[0], 200)
        st, _, _ = self.call("POST", "/api/messages", dict(body, payload={"x": 2}))
        self.assertEqual(st, 409)

    def test_bad_json_and_invalid_act(self):
        st, _, _ = handle_api(self.svc, "POST", "/api/messages", {}, b"{bad", "test-token", self.tok, self.web)
        self.assertEqual(st, 400)
        st2, _, _ = self.call("POST", "/api/messages", {"sender": "a", "recipient": "b", "act": "NOPE", "payload": {}})
        self.assertEqual(st2, 400)

    def test_ack_unknown_and_wrong_recipient(self):
        r = self.call("POST", "/api/messages", {"sender": "pi", "recipient": "kai", "act": "INFORM", "payload": {}})
        mid = json.loads(r[2])["message_id"]
        self.assertEqual(self.call("POST", f"/api/message/{mid}/ack", {"recipient": "other"})[0], 403)
        self.assertEqual(self.call("POST", "/api/message/nope/ack", {"recipient": "kai"})[0], 404)

    def test_static_frontend_served_and_traversal_blocked(self):
        for p, needle in (("/", b"Agent-Bridge-Comm"), ("/app.js", b"loadHealth"), ("/styles.css", b"body")):
            st, h, b = handle_api(self.svc, "GET", p, {}, b"", None, self.tok, self.web)
            self.assertEqual(st, 200, p); self.assertIn(needle, b)
        st, _, _ = handle_api(self.svc, "GET", "/../etc/passwd", {}, b"", None, self.tok, self.web)
        self.assertEqual(st, 404)

    def test_deliver_retry_dead_endpoints(self):
        self.assertEqual(self.call("POST", "/api/deliver", {})[0], 200)
        self.assertEqual(self.call("GET", "/api/dead")[0], 200)
        self.assertEqual(self.call("POST", "/api/message/nope/retry", {})[0], 404)

if __name__ == "__main__":
    unittest.main()
